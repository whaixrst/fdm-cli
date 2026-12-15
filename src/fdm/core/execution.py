"""Pipeline state transitions, execution, manual imports and approvals."""
import shutil
from pathlib import Path
from uuid import uuid4
from . import common as C
from .artifact import checked_artifacts, require_previous, entries, safe
from .runtime import get, lock, save, now
from .pipeline import stage
from ..adapters.registry import run_adapter, get_adapter
from ..validators.structure import check_stage
S=C.STAGES

def execute(a,only=None):
    w=C.workspace()
    with lock(w):
        w,p,r,m,pipe=get(a)
        limit=S.index(stage(only or a.until)) if (only or getattr(a,'until',None)) else len(S)-1
        for s in S[:limit+1]:
            rec=m['stages'][s]; c=pipe['stages'][s]; kind=c['kind']; status=rec['status']
            if status in ('done','approved'):
                checked_artifacts(r,s,rec['artifacts']); continue
            if status=='skipped': continue
            require_previous(r,m,s)
            if kind=='skip':
                rec.update(status='skipped',reason=c['reason']); save(r,m); continue
            if kind=='manual':
                rec['status']='awaiting_review'; m['status']='blocked'; save(r,m)
                print(f'WAIT {s}: {c.get("description", "manual stage")}; fdm import / approve'); return
            if status in ('running','failed') and not get_adapter(kind).reusable_submission:
                if not getattr(a,'retry',False): raise ValueError('External stage interrupted/failed; verify it stopped, then resume --retry or create new run')
                archive=r/'attempts'/s/(uuid4().hex); archive.parent.mkdir(parents=True,exist_ok=True); (r/s).rename(archive); (r/s).mkdir(); rec.setdefault('attempts',[]).append({'archive':archive.relative_to(r).as_posix(),'error':rec.get('error'),'at':now()}); save(r,m)
            if status=='awaiting_review': print('WAIT '+s+' (manual override; approve)'); return
            rec.update(status='running',started_at=now()); m['status']='running'; save(r,m)
            try:
                run_adapter(w,p,r,m,s,c); check_stage(r,s); rec.update(status='done',artifacts=entries(r,s),finished_at=now()); rec.pop('error',None); save(r,m)
                print('DONE '+s)
            except Exception as e:
                rec.update(status='failed',error=str(e)); m['status']='failed'; save(r,m); raise
        m['status']='completed' if all(v['status'] in ('done','approved','skipped') for v in m['stages'].values()) else 'paused'; save(r,m); print(m['status'])
def import_artifacts(a):
    w=C.workspace()
    with lock(w):
        w,p,r,m,pipe=get(a); s=stage(a.stage); rec=m['stages'][s]; require_previous(r,m,s)
        if rec['status'] in ('done','approved','skipped','running'): raise ValueError('Stage immutable or running; create new run')
        if rec.get('prompt_id') or rec.get('submission_uncertain'): raise ValueError('Comfy job may still exist; inspect and create new run before manual override')
        paths=[Path(v).resolve() for v in a.files]
        if any(not v.is_file() for v in paths): raise ValueError('Import accepts existing files only')
        names=[v.name.casefold() for v in paths]
        if len(set(names))!=len(names) or any((r/s/v.name).exists() for v in paths): raise ValueError('Import would overwrite artifacts; use new names/run')
        for v in paths: shutil.copy2(v,safe(r/s,v.name))
        rec.update(status='awaiting_review',artifacts=entries(r,s),manual_override=pipe['stages'][s]['kind']!='manual'); m['status']='blocked'; save(r,m); print('Imported; explicit approval required: '+s)
def approve(a):
    w=C.workspace()
    with lock(w):
        w,p,r,m,pipe=get(a); s=stage(a.stage); rec=m['stages'][s]; require_previous(r,m,s)
        if rec['status'] in ('done','approved','skipped','running'): raise ValueError('Stage immutable or running')
        if rec.get('prompt_id') or rec.get('submission_uncertain'): raise ValueError('Comfy job may still exist; inspect and create a new run')
        if not a.note.strip(): raise ValueError('Human review note required')
        check_stage(r,s); rec.update(status='approved',artifacts=entries(r,s),approval={'by':a.by,'note':a.note,'at':now()}); m['status']='completed' if all(v['status'] in ('done','approved','skipped') for v in m['stages'].values()) else 'paused'; save(r,m); print('Approved '+s)
