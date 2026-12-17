"""Pipeline state transitions, execution, manual imports and approvals."""
import shutil
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from . import common as C
from .artifact import checked_artifacts, entries, safe, files, reject_link
from .runtime import get, lock, save, now
from .diagnostics import event, error_fields
from ..adapters.registry import run_adapter, get_adapter
from ..validators.structure import check_stage
from .v3 import is_v3, stage_order, stage_name, require_dependencies, check_outputs
from .run_view import (print_stage_start, print_stage_done, plan_detail,
                       print_plan, run_snapshot, print_progress_table)
S = C.STAGES


def _archive(r,s,rec):
    # Failed output is evidence, never silently part of the next attempt.
    files(r/s)
    archive = safe(r, 'attempts/'+s+'/'+uuid4().hex)
    archive.parent.mkdir(parents=True,exist_ok=True)
    (r/s).rename(archive)
    (r/s).mkdir()
    rec.setdefault('attempts',[]).append({'archive':archive.relative_to(r).as_posix(),'error':rec.get('error'),'at':now()})
    rec.update(artifacts=[])
    rec.pop('typed_artifacts',None)
    rec.pop('manual_override',None)
    rec.pop('imported_at',None)
    rec.pop('slicer_receipt',None)
    event('stage.archived',stage=s,archive=archive.relative_to(r).as_posix())


def execute(a,only=None):
    w = C.workspace()
    with lock(w):
        w,p,r,m,pipe = get(a)
        until = only or getattr(a,'until',None)
        order=stage_order(pipe)
        limit = order.index(stage_name(pipe,until)) if until else len(order)-1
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
                checked_artifacts(r,s,rec['artifacts'])
                event('stage.reused',stage=s,status=status,artifact_count=len(rec['artifacts']))
                continue
            if status=='skipped':
                continue
            require_dependencies(r,m,pipe,s)
            # A successfully executed planner may legitimately refuse automatic
            # manufacturing. Treat this as an actionable stop, not a failed job.
            if kind == 'dfam' and c.get('operation') in ('manufacture', 'manufacture_v2'):
                plan = plan_detail(r, m, pipe)
                if plan and plan.get('decision') == 'manual_required':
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
                _archive(r,s,rec)
                save(r,m)
            print_stage_start(s, position, len(order), kind)
            rec.update(status='running',started_at=now())
            m['status']='running'
            save(r,m)
            started=time.monotonic()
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
            except Exception as e:
                print('\n[' + s.upper() + '] FAILED: ' + str(e))
                print('  Run logs: ' + str(r / 'logs'))
                print('  Inspect: fdm report ' + a.project + ' --run ' + a.run)
                rec.update(status='failed',error=str(e))
                m['status']='failed'
                save(r,m)
                event('stage.failed',level='ERROR',stage=s,adapter=kind,duration_ms=round((time.monotonic()-started)*1000),**error_fields(e))
                raise
        m['status']='completed' if all(v['status'] in ('done','approved','skipped') for v in m['stages'].values()) else 'paused'
        save(r,m)
        event('run.state',status=m['status'])
        print('\nRun status: ' + m['status'])
        print('  Completed: ' + str(run_snapshot(r, m, pipe)['completed']) +
              '/' + str(len(order)) + ' stages')
        print('  Report: fdm report ' + a.project + ' --run ' + a.run)
        print_progress_table(run_snapshot(r,m,pipe))


def import_artifacts(a):
    w = C.workspace()
    with lock(w):
        w,p,r,m,pipe = get(a)
        s = stage_name(pipe,a.stage)
        kind = pipe['stages'][s]['kind']
        if is_v3(pipe):
            if kind in ('slice-audit', 'recolor'):
                raise ValueError('Independent audit or recolor stage cannot be imported manually; re-run the stage')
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
        failed = rec['status']=='failed'
        existing = entries(r,s)
        if not failed and existing != rec.get('artifacts',[]):
            raise ValueError('Untracked or changed stage files; move them out before import')
        if not failed and any(Path(v['path']).name.casefold() in names for v in existing):
            raise ValueError('Import would overwrite artifacts; use new names/run')
        # Stage source bytes before archiving: explicit import of a selected failed output is allowed.
        with TemporaryDirectory(prefix='fdm-import-',dir=r) as tmp:
            for v in paths:
                shutil.copy2(v,Path(tmp)/v.name)
            if failed:
                _archive(r,s,rec)
                save(r,m)
            for v in paths:
                shutil.copy2(Path(tmp)/v.name,safe(r/s,v.name))
        rec.update(status='awaiting_review',artifacts=entries(r,s),manual_override=kind!='manual',imported_at=now())
        rec.pop('error',None)
        m['status']='blocked'
        save(r,m)
        event('stage.imported',stage=s,artifact_count=len(rec['artifacts']),manual_override=rec['manual_override'])
        print('Imported; explicit approval required: '+s)


def approve(a):
    w = C.workspace()
    with lock(w):
        w,p,r,m,pipe = get(a)
        s = stage_name(pipe,a.stage)
        rec = m['stages'][s]
        if is_v3(pipe) and pipe['stages'][s]['kind'] == 'bambu':
            raise ValueError('A v3 Bambu stage must execute the slicer; use a new Run')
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
        if is_v3(pipe):
            rec['typed_artifacts']=check_outputs(r,s,pipe['stages'][s])
        else:
            check_stage(r,s)
        rec.update(status='approved',approval={'by':a.by.strip(),'note':a.note.strip(),'at':now()})
        rec.pop('error',None)
        m['status']='completed' if all(v['status'] in ('done','approved','skipped') for v in m['stages'].values()) else 'paused'
        save(r,m)
        event('stage.approved',stage=s,artifact_count=len(rec['artifacts']),status=m['status'])
        print('Approved '+s)
