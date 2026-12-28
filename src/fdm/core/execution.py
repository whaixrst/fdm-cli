"""Pipeline state transitions, execution, manual imports and approvals."""
import time
from contextlib import nullcontext
from pathlib import Path
from . import common as C
from .artifact import checked_artifacts, entries, files, reject_link, safe, sha
from .runtime import get, lock, save, now
from .diagnostics import event, error_fields
from .run_policy import manual_plan as blocking_plan, retry_blocker
from .delivery_policy import check_completion, requires_independent_execution
from .stage_transactions import commit_stage, recover_transactions
from ..adapters.registry import run_adapter, get_adapter
from ..validators.frozen_evidence import verify_design_receipt
from ..validators.structure import check_stage
from ..slicing.package_receipt import verify_package_handoff
from ..recolor import inspect_source, is_recolor_source
from .v3 import is_v3, stage_order, stage_name, require_dependencies, check_outputs
from .run_view import (print_stage_start, print_stage_done,
                       print_plan, run_snapshot, print_progress_table)
S = C.STAGES


def execute(a, only=None, *, workspace=None, locked=False):
    w = workspace or C.workspace()
    with nullcontext() if locked else lock(w):
        w,p,r,m,pipe = get(a, workspace=w)
        proof = getattr(a, 'proposal', None)
        if proof is not None:
            from .assistant import check_proposal
            if only or getattr(a, 'until', None) or getattr(a, 'retry', False) or a.target != 'recolor':
                raise ValueError('Only a single recolor stage can be confirmed')
            check_proposal(p, r, m, pipe, proof)
        recover_transactions(r, m)
        verify_design_receipt(r, m)
        target = getattr(a, 'target', None)
        if target is not None:
            from .changes import scope
            selected, _ = scope(pipe, target)
            for key, record in m['stages'].items():
                if key not in selected and (record['status'] in ('running', 'failed')
                                            or record.get('submission_uncertain')):
                    raise ValueError('Resolve interrupted stage before targeted execution: ' + key)
        until = only or getattr(a,'until',None)
        order = selected if target is not None else stage_order(pipe)
        limit = order.index(stage_name(pipe,until)) if until else len(order)-1
        for key in order[:limit+1]:
            record = m['stages'][key]
            if record['status'] in ('running', 'failed'):
                # Known ComfyUI jobs can only resume their existing prompt.
                if getattr(a, 'retry', False) or record.get('submission_uncertain'):
                    reason = retry_blocker(pipe['stages'][key], record)
                    if reason:
                        raise ValueError(reason)
        if getattr(a, 'retry', False) and target is None:
            from .pipeline_refresh import refresh_run_pipeline_locked
            if refresh_run_pipeline_locked(
                    w, p, r, m, pipe, reason='retry failed stage') is not None:
                m = C.load(r / 'manifest.json')
                pipe = C.load(r / 'pipeline.snapshot.json')
        print(f'FDM | {m["project"]} | Run {r.name}')
        print(f'Progress: {sum(m["stages"][n]["status"] in ("done", "approved", "skipped") for n in order)}/{len(order)} stages')
        print('Run directory: ' + str(r), flush=True)
        print_progress_table(run_snapshot(r,m,pipe))
        for position, s in enumerate(order[:limit+1], 1):
            rec = m['stages'][s]
            c = pipe['stages'][s]
            kind, status = c['kind'], rec['status']
            event('stage.inspect',level='DEBUG',stage=s,adapter=kind,status=status)
            if status in ('done','approved'):
                check_completion(pipe, s, rec)
                checked_artifacts(r,s,rec['artifacts'])
                event('stage.reused',stage=s,status=status,artifact_count=len(rec['artifacts']))
                continue
            if status=='skipped':
                continue
            require_dependencies(r,m,pipe,s)
            # A successfully executed planner may legitimately refuse automatic
            # manufacturing. Treat this as an actionable stop, not a failed job.
            plan = blocking_plan(r, m, pipe, c)
            if plan:
                # Preserve the established CLI contract: requesting an
                # unsafe manufacture returns nonzero and records FAILED.
                # Planning itself remains a completed, useful stage.
                reason = ('Manufacture blocked by plan: ' +
                          ', '.join(plan.get('blockers', [])))
                rec.update(status='failed', error=reason)
                m['status'] = 'failed'
                save(r, m)
                print('\nMANUAL GEOMETRY REVIEW REQUIRED')
                print_plan(plan)
                print('  Inspect: ' + str(plan.get('path', 'plan/manufacturing-plan.json')))
                print('  Report: fdm report ' + a.project + ' --run ' + a.run)
                event('stage.failed', level='ERROR', stage=s,
                      reason='manual_manufacturing_required')
                raise ValueError(reason)
            if kind=='skip':
                if files(r/s):
                    raise ValueError('Skipped stage contains files: '+s)
                rec.update(status='skipped',reason=c['reason'])
                save(r,m)
                event('stage.skipped',stage=s)
                continue
            if status=='awaiting_review' or kind=='manual':
                if status not in ('pending','awaiting_review'):
                    raise ValueError('Failed manual stage requires explicit import: '+s)
                rec['status']='awaiting_review'
                m['status']='blocked'
                save(r,m)
                event('stage.blocked',stage=s,adapter=kind,action='import/approve')
                event('run.state',status='blocked')
                print(f'\n[{position:02}/{len(order):02}] {s.upper()} | WAITING FOR HUMAN REVIEW')
                print('  ' + c.get('description', 'Manual stage'))
                print('  Import: fdm import ' + a.project + ' --run ' + a.run + ' ' + s + ' FILE')
                print('  Report: fdm report ' + a.project + ' --run ' + a.run)
                print_progress_table(run_snapshot(r,m,pipe))
                return
            if status=='pending' and files(r/s):
                raise ValueError('Untracked stage files; move them out and import explicitly: '+s)
            if status in ('running','failed') and not get_adapter(kind).reusable_submission:
                if not getattr(a,'retry',False):
                    raise ValueError('External stage interrupted/failed; verify it stopped, then resume --retry or create new run')
                if rec.get('retry_archive_ready') is not True:
                    commit_stage(r, m, s)
                rec = m['stages'][s]
                if files(r/s):
                    raise ValueError('Unexpected files in prepared retry directory: '+s)
            print_stage_start(s, position, len(order), kind)
            rec.pop('retry_archive_ready', None)
            if proof is not None:
                rec['confirmed_proposal'] = {**proof, 'at': now()}
            else:
                rec.pop('confirmed_proposal', None)
            rec.update(status='running',started_at=now())
            m['status']='running'
            save(r,m)
            started=time.monotonic()
            if status in ('running', 'failed'):
                if rec.get('prompt_id') and get_adapter(kind).reusable_submission:
                    event('stage.resuming', stage=s, adapter=kind, reason='existing_prompt')
                else:
                    event('stage.retrying', stage=s, adapter=kind,
                          reason='previous_failure' if status == 'failed' else 'interrupted')
            event('stage.started',stage=s,adapter=kind)
            try:
                run_adapter(w,p,r,m,s,c)
                event('stage.validating',stage=s)
                if is_v3(pipe):
                    rec['typed_artifacts']=check_outputs(r,s,c)
                else:
                    check_stage(r,s)
                rec.update(status='done',artifacts=entries(r,s),finished_at=now())
                rec.pop('error',None)
                save(r,m)
            except Exception as e:
                print('\n[' + s.upper() + '] FAILED: ' + str(e))
                print('  Run logs: ' + str(r / 'logs'))
                print('  Inspect: fdm report ' + a.project + ' --run ' + a.run)
                rec.update(status='failed',error=str(e))
                m['status']='failed'
                save(r,m)
                event('stage.failed',level='ERROR',stage=s,adapter=kind,duration_ms=round((time.monotonic()-started)*1000),**error_fields(e))
                raise
            else:
                event('stage.completed',stage=s,adapter=kind,duration_ms=round((time.monotonic()-started)*1000),artifact_count=len(rec['artifacts']),artifact_bytes=sum(x['bytes'] for x in rec['artifacts']))
                manual_plan = print_stage_done(s, r, m, pipe,
                                              round((time.monotonic()-started)*1000))
                if manual_plan:
                    print('\nSTOP: the manufacturing plan requires human review.')
                    print('  Review: ' + str(r / s / 'manufacturing-plan.json'))
                    print('  Next: fdm session ' + a.project)
                    print_progress_table(run_snapshot(r,m,pipe))
                    if position - 1 < limit:
                        # The caller requested later stages; reject that
                        # request rather than report a successful full run.
                        continue
                    m['status'] = 'blocked'
                    save(r, m)
                    event('run.state', status='blocked', reason='manual_manufacturing_required')
                    return
        m['status']='completed' if all(v['status'] in ('done','approved','skipped') for v in m['stages'].values()) else 'paused'
        if target is not None and any(v['status'] == 'awaiting_review' for v in m['stages'].values()):
            m['status'] = 'blocked'
        save(r,m)
        event('run.state',status=m['status'])
        print('\nRun status: ' + m['status'])
        print('  Completed: ' + str(run_snapshot(r, m, pipe)['completed']) +
              '/' + str(len(pipe['stages'])) + ' stages')
        print('  Report: fdm report ' + a.project + ' --run ' + a.run)
        print_progress_table(run_snapshot(r,m,pipe))


def import_artifacts(a, *, locked=False, workspace=None):
    """Import stage files. locked=True means the caller already holds the workspace lock."""
    w = workspace or C.workspace()

    def publish():
        _, _, r, m, pipe = get(a, workspace=w)
        recover_transactions(r, m)
        verify_design_receipt(r, m)
        s = stage_name(pipe,a.stage)
        kind = pipe['stages'][s]['kind']
        if s=='generate' and m.get('agent_design'):
            raise ValueError('更换 Agent 模型需要重新规划和复测')
        if is_v3(pipe):
            if kind in ('slice-audit', 'recolor') or requires_independent_execution(pipe, pipe['stages'][s]):
                raise ValueError('Independent stage cannot be imported manually; re-run the stage')
            if kind == 'bambu':
                raise ValueError('A v3 Bambu stage must execute the slicer; use an explicit manual stage in a new Run for external slicing')
        rec = m['stages'][s]
        require_dependencies(r,m,pipe,s)
        if rec['status'] not in ('pending','awaiting_review','failed') or kind=='skip':
            raise ValueError('Stage immutable, skipped or running; create new run')
        if rec.get('prompt_id') or rec.get('submission_uncertain'):
            raise ValueError('Comfy job may still exist; inspect and create new run before manual override')
        paths = [Path(v).absolute() for v in a.files]
        for v in paths:
            reject_link(v)
            if not v.is_file():
                raise ValueError('Import accepts existing regular files only')
        names = [v.name.casefold() for v in paths]
        if not names or len(set(names))!=len(names):
            raise ValueError('Duplicate or missing import files')
        if (rec['status'] == 'awaiting_review' and rec.get('last_import_files')
                and set(rec['last_import_files']) == {path.name for path in paths}
                and all(sha(path) == rec['last_import_files'][path.name] for path in paths)):
            checked_artifacts(r, s, rec['artifacts'])
            if is_recolor_source(pipe, s):
                inspect_source(safe(r, 'source/source.3mf'))
            print('Recovered import receipt; explicit approval required: '+s)
            return
        if pipe.get('route') == 'recolor' and s == 'color-plan':
            from ..regions import SCHEMA, resolve_regions
            for path in paths:
                if path.name == 'color-plan.json':
                    plan = C.load(path)
                    if isinstance(plan, dict) and plan.get('schema') == SCHEMA:
                        resolve_regions(r / 'source/source.3mf', plan)
        failed = rec['status']=='failed'
        existing = entries(r,s)
        if failed and rec.get('retry_archive_ready') and existing:
            raise ValueError('Unexpected files in prepared retry directory: '+s)
        if not failed and existing != rec.get('artifacts',[]):
            raise ValueError('Untracked or changed stage files; move them out before import')
        if not failed and any(Path(v['path']).name.casefold() in names for v in existing):
            raise ValueError('Import would overwrite artifacts; use new names/run')
        commit_stage(r, m, s, sources=paths, manual_override=kind!='manual',
                     check_prepared=(lambda folder: inspect_source(safe(folder, 'source.3mf')))
                     if is_recolor_source(pipe, s) else None)
        rec = m['stages'][s]
        event('stage.imported',stage=s,artifact_count=len(rec['artifacts']),manual_override=rec['manual_override'])
        print('Imported; explicit approval required: '+s)

    if locked:
        publish()
    else:
        with lock(w):
            publish()


def approve(a, *, locked=False, workspace=None):
    w = workspace or C.workspace()
    with nullcontext() if locked else lock(w):
        w,p,r,m,pipe = get(a, workspace=w)
        recover_transactions(r, m)
        verify_design_receipt(r, m)
        s = stage_name(pipe,a.stage)
        rec = m['stages'][s]
        if is_v3(pipe) and pipe['stages'][s]['kind'] == 'bambu':
            raise ValueError('A v3 Bambu stage must execute the slicer; use a new Run')
        if requires_independent_execution(pipe, pipe['stages'][s]):
            raise ValueError('Manufacturing evidence requires this stage to run independently')
        require_dependencies(r,m,pipe,s)
        if rec['status']!='awaiting_review' or pipe['stages'][s]['kind']=='skip':
            raise ValueError('Approval requires awaiting_review; use fdm import first')
        if rec.get('prompt_id') or rec.get('submission_uncertain'):
            raise ValueError('Comfy job may still exist; inspect and create new run')
        if type(rec.get('manual_override')) is not bool or not rec.get('artifacts'):
            raise ValueError('Approval requires explicit fdm import')
        if not a.by.strip() or not a.note.strip():
            raise ValueError('Human reviewer name and review note required')
        checked_artifacts(r,s,rec['artifacts'])
        if is_recolor_source(pipe, s):
            inspect_source(safe(r, 'source/source.3mf'))
        if is_v3(pipe):
            rec['typed_artifacts']=check_outputs(r,s,pipe['stages'][s])
            verify_package_handoff(r, m, s, pipe['stages'][s])
        else:
            check_stage(r,s)
        rec.update(status='approved',approval={'by':a.by.strip(),'note':a.note.strip(),'at':now()})
        rec.pop('error',None)
        m['status']='completed' if all(v['status'] in ('done','approved','skipped') for v in m['stages'].values()) else 'paused'
        if is_v3(pipe) and s == 'review':
            from .delivery_policy import MANUFACTURING, review_binding
            if pipe.get('release_grade') == MANUFACTURING:
                from ..validators.gate import report
                rec['approval']['delivery_binding'] = review_binding(m)
                proof = report(r, m)
                if not proof['ok'] or proof['validation_grade'] != MANUFACTURING:
                    raise ValueError('制造证据复核失败，未写入终审。' + ' / '.join(proof['issues']))
        save(r,m)
        event('stage.approved',stage=s,artifact_count=len(rec['artifacts']),status=m['status'])
        print('Approved '+s)
